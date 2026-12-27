"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Users,
  Send,
  Mail,
  ExternalLink,
  Sparkles,
  Calendar,
  Compass,
  Briefcase,
  Database,
  Search,
  LogOut,
  Settings,
  FileText,
} from "lucide-react";
import { authFetch } from "@/lib/auth-fetch";
import PortalDialogs from "@/components/portal/PortalDialogs";
import { fetchCohortCapacities, SanctuaryCohortStatus, fetchDraftStats } from "@/lib/sidecar-api";
import NativeFormsModal from "@/components/portal/NativeFormsModal";
import ClinicalCopilotDrawer from "@/components/portal/ClinicalCopilotDrawer";
import VoiceConsultationModal from "@/components/portal/VoiceConsultationModal";
import GlobalCommandPaletteModal from "@/components/portal/GlobalCommandPaletteModal";
import PasteConfirmationModal, { type ConfirmationDetails } from "@/components/portal/crm/PasteConfirmationModal";

interface OperatorIdentity {
  email: string;
  full_name: string;
  role: string;
}

/** Removes guest details the portal kept in this browser, which may be shared. The remembered sign-in email stays. */
function clearPortalStorage() {
  try {
    window.localStorage.removeItem("kai_attendee_board_rows_v2"); // written by older versions
    for (const key of Object.keys(window.sessionStorage)) {
      if (key.startsWith("kai:")) window.sessionStorage.removeItem(key);
    }
  } catch {
    // Storage is blocked, so nothing was saved.
  }
}

function OperatorSessionBadge() {
  const [operator, setOperator] = useState<OperatorIdentity | null>(null);
  const [signingOut, setSigningOut] = useState(false);

  useEffect(() => {
    let active = true;
    authFetch("/api/auth/me")
      .then(async (res) => {
        if (active && res.ok) setOperator(await res.json());
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const signOut = async () => {
    setSigningOut(true);
    try {
      await authFetch("/api/auth/operator/logout", { method: "POST" });
    } finally {
      clearPortalStorage();
      window.location.assign("/portal/login");
    }
  };

  return (
    <div className="flex items-center gap-2 pl-2 border-l border-[#E5DDD0]">
      <div className="hidden xl:block text-right leading-tight">
        <p className="text-xs font-medium text-[#2D3E35]" title={operator?.email}>{operator?.full_name ?? "Checking session…"}</p>
        <p className="text-[10px] text-emerald-700">{operator ? "Session active" : ""}</p>
      </div>
      {operator && (
        <span className="text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-200">
          Admin
        </span>
      )}
      <button
        type="button"
        onClick={signOut}
        aria-label="Sign out"
        disabled={signingOut}
        className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4] disabled:opacity-60 transition-colors"
      >
        <LogOut className="w-3.5 h-3.5" />
        <span className="hidden sm:inline">Sign out</span>
      </button>
    </div>
  );
}

export default function PortalLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  // Sign-in and password reset render without the operator shell.
  if (pathname === "/portal/login" || pathname === "/portal/reset-password") {
    return <>{children}</>;
  }
  return <AuthenticatedPortalShell>{children}</AuthenticatedPortalShell>;
}

function AuthenticatedPortalShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [cohorts, setCohorts] = useState<SanctuaryCohortStatus[]>([]);
  const [isFormsOpen, setIsFormsOpen] = useState(false);
  const [isCopilotOpen, setIsCopilotOpen] = useState(false);
  const [copilotInitialQuery, setCopilotInitialQuery] = useState<string | undefined>(undefined);
  const [copilotInitialMode, setCopilotInitialMode] = useState<any>(undefined);
  const [copilotGuestContext, setCopilotGuestContext] = useState<Record<string, unknown> | undefined>(undefined);
  const [isVoiceOpen, setIsVoiceOpen] = useState(false);
  const [isCommandPaletteOpen, setIsCommandPaletteOpen] = useState(false);
  const [paste, setPaste] = useState<{ onUse?: (details: ConfirmationDetails) => void } | null>(null);
  const [pendingDraftsCount, setPendingDraftsCount] = useState<number>(0);

  const loadDraftsCount = async () => {
    try {
      const stats = await fetchDraftStats();
      setPendingDraftsCount(stats.total_pending);
    } catch (err) {
      console.error(err);
    }
  };

  const loadTelemetry = async () => {
    try {
      const data = await fetchCohortCapacities();
      setCohorts(data);
    } catch (err) {
      console.error(err);
    }
  };

  useEffect(() => {
    let active = true;
    const fetchTelemetry = async () => {
      try {
        const data = await fetchCohortCapacities();
        if (active) setCohorts(data);
        await loadDraftsCount();
      } catch (err) {
        console.error(err);
      }
    };
    fetchTelemetry();
    window.addEventListener("drafts-updated", loadDraftsCount);

    const handleOpenCopilot = (e: Event) => {
      const customEvent = e as CustomEvent<{
        query?: string;
        mode?: any;
        guestName?: string;
        guestContext?: Record<string, unknown>;
      }>;
      if (customEvent.detail?.query) {
        setCopilotInitialQuery(customEvent.detail.query);
      }
      if (customEvent.detail?.mode) {
        setCopilotInitialMode(customEvent.detail.mode);
      }
      if (customEvent.detail?.guestName) {
        setCopilotGuestContext({
          name: customEvent.detail.guestName,
          active_guest_name: customEvent.detail.guestName,
        });
      } else if (customEvent.detail?.guestContext) {
        setCopilotGuestContext(customEvent.detail.guestContext);
      }
      setIsCopilotOpen(true);
    };
    window.addEventListener("kai:copilot:open", handleOpenCopilot);

    const handleOpenVoice = () => setIsVoiceOpen(true);
    window.addEventListener("kai:voice:open", handleOpenVoice);

    const handleOpenVax = (e: Event) => setPaste({ onUse: (e as CustomEvent).detail?.onUse });
    window.addEventListener("kai:vax:open", handleOpenVax);

    // Global Shortcuts: Cmd/Ctrl+K (Command Palette) & Cmd/Ctrl+Shift+V (Push-to-Talk Copilot)
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setIsCommandPaletteOpen((prev) => !prev);
      } else if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "v") {
        e.preventDefault();
        setIsCopilotOpen(true);
        setTimeout(() => {
          window.dispatchEvent(new CustomEvent("kai:copilot:voice"));
        }, 120);
      }
    };
    window.addEventListener("keydown", handleGlobalKeyDown);

    const interval = setInterval(fetchTelemetry, 20000);
    return () => {
      active = false;
      clearInterval(interval);
      window.removeEventListener("drafts-updated", loadDraftsCount);
      window.removeEventListener("kai:copilot:open", handleOpenCopilot);
      window.removeEventListener("kai:voice:open", handleOpenVoice);
      window.removeEventListener("kai:vax:open", handleOpenVax);
      window.removeEventListener("keydown", handleGlobalKeyDown);
    };
  }, []);

  // 5-Tab Plain-English Advisor Navigation (consolidated from 12 routes)
  const primaryNavItems = [
    {
      href: "/portal/crm",
      label: "Guests & Bookings",
      icon: Database,
      matches: ["/portal/crm", "/portal", "/portal/reconciliation"],
    },
    {
      href: "/portal/drafts",
      label: "Inbox & Approvals",
      icon: Send,
      badge: pendingDraftsCount > 0 ? String(pendingDraftsCount) : undefined,
      matches: ["/portal/drafts", "/portal/emails", "/portal/campaigns"],
    },
    {
      href: "/portal/calendar",
      label: "Calendar",
      icon: Calendar,
      matches: ["/portal/calendar"],
    },
    {
      href: "/portal/travel-logistics",
      label: "Destinations & Vendors",
      icon: Compass,
      matches: ["/portal/travel-logistics", "/portal/vendors", "/portal/leads"],
    },
    {
      href: "/portal/staff",
      label: "Settings",
      icon: Settings,
      matches: ["/portal/staff", "/portal/automations"],
    },
  ];

  // Contextual 0-hop sub-navigation pills inside each multi-page hub
  const hubSubLinks: Array<{ href?: string; label: string; icon: React.ElementType; onClick?: () => void }> =
    pathname === "/portal/crm" || pathname === "/portal" || pathname === "/portal/reconciliation"
      ? [
          { href: "/portal/crm", label: "Guests and bookings", icon: Database },
          { href: "/portal", label: "Incoming Inquiries", icon: Users },
        ]
      : pathname === "/portal/drafts" || pathname === "/portal/emails" || pathname === "/portal/campaigns"
      ? [
          { href: "/portal/drafts", label: "To approve", icon: Send },
          { href: "/portal/emails", label: "Emails", icon: Mail },
          { href: "/portal/campaigns", label: "Group texts", icon: Sparkles },
        ]
      : pathname === "/portal/travel-logistics" || pathname === "/portal/vendors" || pathname === "/portal/leads"
      ? [
          { href: "/portal/travel-logistics", label: "Weather, Maps & Dining", icon: Compass },
          { href: "/portal/vendors", label: "Vendors & Suppliers", icon: Briefcase },
          { href: "/portal/leads", label: "Partner Studios", icon: Sparkles },
        ]
      : pathname === "/portal/staff" || pathname === "/portal/automations"
      ? [
          { href: "/portal/staff", label: "Team & Staff", icon: Users },
          { href: "/portal/automations", label: "Automations", icon: Sparkles },
          { label: "Public Booking Forms", icon: FileText, onClick: () => setIsFormsOpen(true) },
        ]
      : [];

  return (
    <div className="-mt-20 min-h-screen bg-[#FAF7F2] text-[#2D3E35] flex flex-col font-sans selection:bg-[#5C6B5E] selection:text-[#FAF7F2]">
      {/* Top Founder Operator Header */}
      <header className="sticky top-0 z-40 bg-[#FAF7F2]/90 backdrop-blur-md border-b border-[#E5DDD0]">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="flex items-center justify-between h-15">
            {/* Left: Branding */}
            <div className="flex items-center space-x-3">
              <Link href="/portal" className="group flex items-center space-x-2">
                <img
                  src="/kai-logo.png"
                  alt="KAI Wellness Retreats"
                  className="w-7 h-7 rounded-full object-contain"
                />
                <span className="font-serif text-xl font-bold tracking-tight text-[#2D3E35] group-hover:text-[#C07D63] transition-colors">
                  KAI
                </span>
                <span className="text-[10px] font-semibold tracking-wider uppercase bg-[#2D3E35] text-[#FAF7F2] px-1.5 py-0.5 rounded">
                  PORTAL
                </span>
              </Link>
            </div>

            {/* Right: Minimal Utility Bar (VAX/Voice/Forms live inside CRM, Ask KAI & ⌘K) */}
            <div className="flex items-center space-x-1.5 whitespace-nowrap">
              <button
                onClick={() => setIsCommandPaletteOpen(true)}
                className="inline-flex items-center space-x-1.5 px-2.5 py-1 text-xs text-[#5C6B5E] hover:text-[#2D3E35] bg-[#F2ECE4] hover:bg-[#EBE3D8] border border-[#E5DDD0] rounded-md transition-all cursor-pointer"
                title="Search or Run Command (⌘K / Ctrl+K)"
              >
                <Search className="w-3.5 h-3.5 text-[#5C6B5E]" />
                <span className="hidden sm:inline font-medium">Search</span>
                <kbd className="hidden sm:inline-flex items-center px-1 text-[10px] font-mono bg-white/90 border border-[#E5DDD0] rounded text-[#5C6B5E]">
                  ⌘K
                </kbd>
              </button>

              <Link
                href="/"
                target="_blank"
                title="Open Public Site"
                className="inline-flex items-center space-x-1 px-2 py-1 text-xs text-[#5C6B5E] hover:text-[#2D3E35] border border-[#E5DDD0] rounded-md hover:bg-white/50 transition-colors"
              >
                <ExternalLink className="w-3.5 h-3.5" />
              </Link>
              <OperatorSessionBadge />
            </div>
          </div>

          {/* Clean 5-Tab Navigation Bar */}
          <nav className="flex items-center justify-between gap-3 py-1.5 border-t border-[#E5DDD0]/60">
            <div className="flex items-center space-x-1 overflow-x-auto scrollbar-none">
              {primaryNavItems.map((item) => {
                const isActive = item.matches.includes(pathname);
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-md text-xs font-medium whitespace-nowrap transition-all ${
                      isActive
                        ? "bg-[#2D3E35] text-[#FAF7F2] shadow-2xs"
                        : "text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4]/70"
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    <span>{item.label}</span>
                    {item.badge && (
                      <span
                        className={`text-[10px] px-1.5 py-0.2 rounded-full font-semibold ${
                          isActive
                            ? "bg-amber-400 text-black"
                            : "bg-amber-100 text-amber-900"
                        }`}
                      >
                        {item.badge}
                      </span>
                    )}
                  </Link>
                );
              })}
            </div>

            {hubSubLinks.length > 0 && (
              <div className="hidden md:flex items-center gap-1 bg-[#F2ECE4]/80 p-0.5 rounded-lg border border-[#E5DDD0]">
                {hubSubLinks.map((sub) => {
                  const SubIcon = sub.icon;
                  if (sub.onClick) {
                    return (
                      <button
                        key={sub.label}
                        type="button"
                        onClick={sub.onClick}
                        className="flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-medium text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-white/80 transition-colors cursor-pointer whitespace-nowrap"
                      >
                        <SubIcon className="w-3 h-3 text-[#C07D63]" />
                        <span>{sub.label}</span>
                      </button>
                    );
                  }
                  const subActive = pathname === sub.href;
                  return (
                    <Link
                      key={sub.href}
                      href={sub.href!}
                      className={`flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold transition-colors whitespace-nowrap ${
                        subActive
                          ? "bg-white text-[#2D3E35] shadow-2xs"
                          : "text-[#5C6B5E] hover:text-[#2D3E35]"
                      }`}
                    >
                      <SubIcon className="w-3 h-3 text-[#C07D63]" />
                      <span>{sub.label}</span>
                    </Link>
                  );
                })}
              </div>
            )}
          </nav>
        </div>
      </header>

      {/* Compact Cohort Strip (Hidden on CRM where live cohorts & metrics already sit inline) */}
      {pathname !== "/portal/crm" && cohorts.length > 0 && (
      <section className="bg-[#F2ECE4] border-b border-[#E5DDD0] px-4 py-1.5 text-xs">
        <div className="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center space-x-2 font-medium text-[#2D3E35]">
            <span className="inline-block w-2 h-2 rounded-full bg-[#C07D63]" />
            <span className="font-serif font-semibold text-xs">Places taken</span>
          </div>

          <div className="flex items-center space-x-2 overflow-x-auto py-0.5">
            {cohorts.map((c) => {
              const isNearCap = c.remaining_spots <= 3 && c.remaining_spots > 0;
              const isFull = c.remaining_spots === 0;
              return (
                <div
                  key={c.slug}
                  className={`flex items-center space-x-1.5 px-2 py-0.5 rounded border text-[11px] whitespace-nowrap ${
                    isFull
                      ? "bg-red-50 border-red-200 text-red-800"
                      : isNearCap
                      ? "bg-amber-50 border-amber-200 text-amber-900 font-semibold"
                      : "bg-white/80 border-[#E5DDD0] text-[#2D3E35]"
                  }`}
                >
                  <span className="font-semibold">{c.title}</span>
                  <span className="text-[#5C6B5E]">
                    {(c.crm_confirmed_count ?? 0) + c.staged_count}/{c.capacity_limit}
                  </span>
                  <span
                    className={`text-[10px] px-1 rounded ${
                      isFull
                        ? "bg-red-200 text-red-900"
                        : isNearCap
                        ? "bg-amber-200 text-amber-900"
                        : "bg-emerald-100 text-emerald-800"
                    }`}
                  >
                    {isFull ? "FULL" : `${c.remaining_spots} left`}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      </section>
      )}

      {/* Main Content Workspace */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6">
        {children}
      </main>

      {/* Floating KAI Assistant Trigger (Warm Forest Sage Theme) */}
      {!isCopilotOpen && (
        <div className="fixed bottom-6 right-6 z-40">
          <button
            onClick={() => setIsCopilotOpen(true)}
            className="flex items-center gap-2.5 pl-3 pr-4 py-2.5 rounded-full bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] border border-[#E5DDD0]/25 shadow-[0_12px_32px_rgba(45,62,53,0.28)] transition-all duration-200 hover:scale-[1.03] active:scale-[0.98] cursor-pointer group"
            title="Open the assistant"
          >
            <div className="relative flex items-center justify-center w-7 h-7 rounded-full bg-[#FAF7F2]/10 border border-[#FAF7F2]/20">
              <Sparkles className="w-3.5 h-3.5 text-[#D9967E]" />
              <span className="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full bg-emerald-400 ring-2 ring-[#2D3E35]" />
            </div>
            <div className="text-left leading-tight">
              <span className="text-xs font-semibold text-[#FAF7F2] tracking-tight block">
                Ask KAI
              </span>
              <span className="text-[10px] text-[#FAF7F2]/70 block">
                Advisor Assistant
              </span>
            </div>
          </button>
        </div>
      )}

      {/* Footer */}
      <footer className="bg-[#FAF7F2] border-t border-[#E5DDD0] py-4 text-center text-xs text-[#5C6B5E]">
        <div className="max-w-7xl mx-auto px-4 flex flex-col sm:flex-row items-center justify-between gap-2">
          <div>
            KAI Wellness Retreats &middot; Kareena &amp; Armaan Islam
          </div>
          <div className="text-[11px] text-[#5C6B5E]/90 font-medium">
            Grand Travel &amp; Cruise &middot; ALG Vacations / VAX VacationAccess Partner
          </div>
        </div>
      </footer>

      {/* Modals and Drawers */}
      <PasteConfirmationModal isOpen={paste !== null} onUse={paste?.onUse} onClose={() => setPaste(null)} />
      <GlobalCommandPaletteModal
        isOpen={isCommandPaletteOpen}
        onClose={() => setIsCommandPaletteOpen(false)}
        onOpenVoiceMemo={() => setIsVoiceOpen(true)}
        onOpenFormsHub={() => setIsFormsOpen(true)}
        onOpenCopilot={(query, mode) => {
          setCopilotInitialQuery(query);
          setCopilotInitialMode(mode);
          setIsCopilotOpen(true);
        }}
      />
      <NativeFormsModal isOpen={isFormsOpen} onClose={() => setIsFormsOpen(false)} />
      <ClinicalCopilotDrawer 
        isOpen={isCopilotOpen} 
        onClose={() => {
          setIsCopilotOpen(false);
          setCopilotInitialQuery(undefined);
          setCopilotInitialMode(undefined);
          setCopilotGuestContext(undefined);
        }} 
        guestContext={copilotGuestContext}
        initialQuery={copilotInitialQuery}
        initialMode={copilotInitialMode}
      />
      {isVoiceOpen && (
        <VoiceConsultationModal
          onClose={() => setIsVoiceOpen(false)}
          onSuccess={() => {
            window.dispatchEvent(new Event("intakes-updated"));
            window.dispatchEvent(new Event("drafts-updated"));
          }}
        />
      )}
      <PortalDialogs />
    </div>
  );
}
