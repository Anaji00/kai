"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Cake,
  CheckCircle2,
  CreditCard,
  FileCheck2,
  ListTodo,
  Plane,
  PlaneLanding,
  Plus,
} from "lucide-react";
import { failureText } from "@/lib/api-error";
import {
  CRMAdvisorTaskItem,
  CRMClientItem,
  CRMTaskBucket,
  CRMTodayDeparture,
  CRMTodayResponse,
  CRMTripItem,
  createCrmTask,
  fetchCrmToday,
  updateCrmTask,
} from "@/lib/sidecar-api";
import { addDays, formatDay, officeToday, passportLabel, relativeDays, usd } from "@/lib/crm-display";
import { notify } from "@/lib/portal-dialog";
import AskBox from "@/components/portal/AskBox";
import NewGuestEmails from "./NewGuestEmails";
import StartHere from "./StartHere";
import TaskTemplatePicker from "./TaskTemplatePicker";

interface TodayTabProps {
  /** Changes each time the CRM reloads, so this list reloads with it. 0 means the first load is still running. */
  revision: number;
  clients: CRMClientItem[];
  trips: CRMTripItem[];
  onInspectGuest: (clientId: string) => void;
  onInspectTrip: (tripId: string) => void;
  onNotify: (message: string) => void;
}

const TASK_BUCKETS: Array<{ id: CRMTaskBucket; label: string; className: string }> = [
  { id: "overdue", label: "Overdue", className: "text-rose-800" },
  { id: "today", label: "Due today", className: "text-[#C07D63]" },
  { id: "soon", label: "Next 7 days", className: "text-[#2D3E35]" },
  { id: "later", label: "Later or no date", className: "text-[#5C6B5E]" },
];

const ASSIGNEES = ["Kareena Islam", "Armaan Islam"];

const inputClass = "px-2.5 py-1.5 rounded-lg border border-[#E5DDD0] bg-white text-xs text-[#2D3E35]";
const smallButton =
  "px-2 py-1 rounded-md border border-[#E5DDD0] bg-white hover:bg-[#F2ECE4] text-[11px] font-semibold text-[#2D3E35] cursor-pointer disabled:opacity-50";

function Section({
  icon,
  title,
  count,
  empty,
  children,
}: {
  icon: React.ReactNode;
  title: string;
  count: number;
  empty: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-label={title} className="bg-white rounded-xl border border-[#E5DDD0] p-4 space-y-2">
      <h2 className="flex items-center gap-2 font-serif font-bold text-sm text-[#2D3E35]">
        {icon}
        <span>{title}</span>
        {count > 0 && <span className="text-xs font-sans font-semibold text-[#5C6B5E]">{count}</span>}
      </h2>
      {count === 0 ? <p className="text-xs text-[#5C6B5E]">{empty}</p> : <ul className="divide-y divide-[#E5DDD0]/70">{children}</ul>}
    </section>
  );
}

/** One line that opens the guest or the booking behind it. */
function Row({
  name,
  detail,
  note,
  urgent,
  onOpen,
}: {
  name: string;
  detail: string;
  note: string;
  urgent?: boolean;
  onOpen: () => void;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        className="w-full py-2 flex items-start justify-between gap-3 text-left text-xs rounded-md hover:bg-[#FAF7F2] cursor-pointer"
      >
        <span className="min-w-0">
          <span className="block font-semibold text-[#2D3E35]">{name}</span>
          <span className="block text-[#5C6B5E]">{detail}</span>
        </span>
        <span className={`shrink-0 text-right font-semibold ${urgent ? "text-rose-800" : "text-[#5C6B5E]"}`}>{note}</span>
      </button>
    </li>
  );
}

function TaskRow({
  task,
  busy,
  today,
  onChange,
  onOpenGuest,
}: {
  task: CRMAdvisorTaskItem;
  busy: boolean;
  today: string;
  onChange: (task: CRMAdvisorTaskItem, change: Parameters<typeof updateCrmTask>[1], message: string) => Promise<boolean>;
  onOpenGuest: (clientId: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(task.title);
  const [due, setDue] = useState(task.due_date || "");

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    if (await onChange(task, { title: title.trim(), due_date: due || null }, "Task saved.")) setEditing(false);
  };

  if (editing) {
    return (
      <li className="py-2">
        <form onSubmit={save} className="flex flex-wrap items-center gap-2">
          <input
            aria-label="Task"
            value={title}
            maxLength={200}
            onChange={(e) => setTitle(e.target.value)}
            className={`${inputClass} flex-1 min-w-[180px]`}
          />
          <input aria-label="Due date" type="date" value={due} onChange={(e) => setDue(e.target.value)} className={inputClass} />
          <button type="submit" disabled={busy} className={smallButton}>
            Save
          </button>
          <button type="button" onClick={() => setEditing(false)} className={smallButton}>
            Cancel
          </button>
        </form>
      </li>
    );
  }

  return (
    <li className="py-2 flex flex-wrap items-start justify-between gap-2 text-xs">
      <div className="min-w-0 flex-1 basis-52">
        <div className="font-semibold text-[#2D3E35]">
          {task.priority === "HIGH" && <span className="text-rose-800">High priority: </span>}
          {task.title}
        </div>
        <div className="text-[#5C6B5E]">
          {task.client_id && task.client_name && (
            <button type="button" onClick={() => onOpenGuest(task.client_id!)} className="underline cursor-pointer">
              {task.client_name}
            </button>
          )}
          {task.client_id && task.client_name && ", "}
          {task.due_date ? `due ${formatDay(task.due_date)}` : "no due date"}, {task.assigned_to}
          {task.status === "SNOOZED" && ", snoozed"}
        </div>
        {task.notes && <div className="text-[#5C6B5E] mt-0.5">{task.notes}</div>}
      </div>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          disabled={busy}
          onClick={() => onChange(task, { status: "DONE" }, `Done: ${task.title}`)}
          className="px-2.5 py-1 rounded-md bg-emerald-700 hover:bg-emerald-800 disabled:opacity-50 text-white text-[11px] font-bold cursor-pointer"
        >
          Done
        </button>
        <select
          aria-label={`Snooze ${task.title}`}
          value=""
          disabled={busy}
          onChange={(e) => {
            const until = addDays(today, Number(e.target.value));
            void onChange(task, { status: "SNOOZED", due_date: until }, `Snoozed until ${formatDay(until)}.`);
          }}
          className={smallButton}
        >
          <option value="" disabled>
            Snooze
          </option>
          <option value="1">Tomorrow</option>
          <option value="3">3 days</option>
          <option value="7">1 week</option>
        </select>
        <button
          type="button"
          onClick={() => {
            setTitle(task.title);
            setDue(task.due_date || "");
            setEditing(true);
          }}
          className={smallButton}
        >
          Edit
        </button>
      </div>
    </li>
  );
}

function AddTaskForm({
  clients,
  onAdded,
  onNotify,
}: {
  clients: CRMClientItem[];
  onAdded: () => void;
  onNotify: (message: string) => void;
}) {
  const [title, setTitle] = useState("");
  const [clientId, setClientId] = useState("");
  const [due, setDue] = useState(officeToday);
  const [assignee, setAssignee] = useState(ASSIGNEES[0]);
  const [saving, setSaving] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || saving) return;
    setSaving(true);
    try {
      await createCrmTask({
        title: title.trim(),
        client_id: clientId || undefined,
        client_name: clients.find((c) => c.id === clientId)?.full_name,
        due_date: due || undefined,
        assigned_to: assignee,
      });
      onNotify("Task added.");
      onAdded();
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The task was not saved")}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className="p-3 rounded-lg bg-[#FAF7F2] border border-[#E5DDD0] flex flex-wrap items-center gap-2">
      <input
        aria-label="What needs doing"
        placeholder="What needs doing?"
        required
        maxLength={200}
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        className={`${inputClass} flex-1 min-w-[200px]`}
      />
      <select aria-label="Guest" value={clientId} onChange={(e) => setClientId(e.target.value)} className={`${inputClass} max-w-[180px]`}>
        <option value="">No guest</option>
        {clients.map((c) => (
          <option key={c.id} value={c.id}>
            {c.full_name}
          </option>
        ))}
      </select>
      <input aria-label="Due date" type="date" value={due} onChange={(e) => setDue(e.target.value)} className={inputClass} />
      <select aria-label="Assigned to" value={assignee} onChange={(e) => setAssignee(e.target.value)} className={inputClass}>
        {ASSIGNEES.map((name) => (
          <option key={name}>{name}</option>
        ))}
      </select>
      <button
        type="submit"
        disabled={saving}
        className="px-3 py-1.5 rounded-lg bg-[#2D3E35] hover:bg-[#1f2c25] disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
      >
        {saving ? "Saving..." : "Save task"}
      </button>
    </form>
  );
}

export default function TodayTab({ revision, clients, trips, onInspectGuest, onInspectTrip, onNotify }: TodayTabProps) {
  const [data, setData] = useState<CRMTodayResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  const [busyTaskId, setBusyTaskId] = useState<string | null>(null);
  const [taskPanel, setTaskPanel] = useState<"task" | "checklist" | null>(null);
  const [showLater, setShowLater] = useState(false);

  useEffect(() => {
    if (revision === 0) return;
    let current = true;
    fetchCrmToday()
      .then((res) => {
        if (!current) return;
        setData(res);
        setLoadError(null);
      })
      .catch((err) => current && setLoadError(failureText(err, "Could not load today's list")));
    return () => {
      current = false;
    };
  }, [revision, reloads]);

  const reload = () => setReloads((n) => n + 1);

  const changeTask = async (
    task: CRMAdvisorTaskItem,
    change: Parameters<typeof updateCrmTask>[1],
    message: string
  ): Promise<boolean> => {
    setBusyTaskId(task.id);
    try {
      await updateCrmTask(task.id, change);
      const undo = async () => {
        await updateCrmTask(task.id, { status: task.status, title: task.title, due_date: task.due_date || null });
        reload();
        return `Undone: ${task.title}`;
      };
      notify(message, "success", { label: "Undo", run: undo });
      reload();
      return true;
    } catch (err) {
      onNotify(`Notice: ${failureText(err, "The task was not updated")}`);
      return false;
    } finally {
      setBusyTaskId(null);
    }
  };

  const errorBanner = loadError && (
    <div role="alert" className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-900 flex items-center justify-between gap-3">
      <span>
        {loadError}.{data && " The list below may be out of date."}
      </span>
      <button type="button" onClick={reload} className={smallButton}>
        Try again
      </button>
    </div>
  );

  if (!data) return errorBanner || <p className="p-6 text-xs text-[#5C6B5E]">Loading today&apos;s list...</p>;

  const openTaskCount = TASK_BUCKETS.reduce((sum, bucket) => sum + data.tasks[bucket.id].length, 0);
  const finishTask = (taskId: string) => {
    const task = TASK_BUCKETS.flatMap((bucket) => data.tasks[bucket.id]).find((t) => t.id === taskId);
    if (task) void changeTask(task, { status: "DONE" }, `Done: ${task.title}`);
  };
  const departureRow = (trip: CRMTodayDeparture, note: string) => (
    <Row
      key={trip.trip_id}
      name={trip.client_name}
      detail={
        trip.missing_items.length > 0
          ? `${trip.retreat}. Still needed: ${trip.missing_items.join(", ")}`
          : `${trip.retreat}. Everything is ready.`
      }
      note={note}
      urgent={trip.missing_items.length > 0 && trip.days_until <= 7}
      onOpen={() => onInspectGuest(trip.client_id)}
    />
  );

  return (
    <div className="space-y-3">
      {errorBanner}

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#5C6B5E]">
        <span className="font-semibold text-[#2D3E35]">{formatDay(data.date)}</span>
        {data.drafts_awaiting_review > 0 && (
          <Link
            href="/portal/drafts"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#C07D63]/10 border border-[#C07D63]/40 font-semibold text-[#2D3E35]"
          >
            <FileCheck2 className="w-3.5 h-3.5 text-[#C07D63]" />
            Emails waiting for approval: {data.drafts_awaiting_review}
          </Link>
        )}
      </div>

      <AskBox
        label="Tell or ask Kai"
        placeholder="For example: Called Anna, she is vegetarian. Remind me on Friday."
        examples={["Who still owes money?", "Who is missing a flight?", "How many places are left?", "What can you do?"]}
      />

      <StartHere steps={data.next_steps} onInspectGuest={onInspectGuest} onFinishTask={finishTask} onChanged={reload} onNotify={onNotify} />

      <NewGuestEmails onInspectGuest={onInspectGuest} />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 items-start">
        <section aria-label="Tasks" className="bg-white rounded-xl border border-[#E5DDD0] p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 font-serif font-bold text-sm text-[#2D3E35]">
              <ListTodo className="w-4 h-4 text-[#C07D63]" />
              <span>Tasks</span>
            </h2>
            <div className="flex items-center gap-1.5">
              {(["task", "checklist"] as const).map((panel) => (
                <button
                  key={panel}
                  type="button"
                  aria-expanded={taskPanel === panel}
                  onClick={() => setTaskPanel((open) => (open === panel ? null : panel))}
                  className={`${smallButton} inline-flex items-center gap-1`}
                >
                  {taskPanel !== panel && <Plus className="w-3 h-3" />}
                  {taskPanel === panel ? "Close" : `Add ${panel}`}
                </button>
              ))}
            </div>
          </div>
          {taskPanel === "checklist" && (
            <TaskTemplatePicker
              trips={trips}
              onError={(message) => onNotify(`Notice: ${message}`)}
              onAdded={(message) => {
                onNotify(message);
                setTaskPanel(null);
                reload();
              }}
            />
          )}
          {taskPanel === "task" && (
            <AddTaskForm
              clients={clients}
              onNotify={onNotify}
              onAdded={() => {
                setTaskPanel(null);
                reload();
              }}
            />
          )}
          {openTaskCount === 0 && <p className="text-xs text-[#5C6B5E]">No open tasks.</p>}
          {TASK_BUCKETS.map((bucket) => {
            const tasks = data.tasks[bucket.id];
            if (tasks.length === 0) return null;
            const collapsed = bucket.id === "later" && !showLater;
            return (
              <div key={bucket.id}>
                <div className={`flex items-center justify-between text-xs font-bold ${bucket.className}`}>
                  <h3>
                    {bucket.label} ({tasks.length})
                  </h3>
                  {bucket.id === "later" && (
                    <button type="button" onClick={() => setShowLater((open) => !open)} className="font-semibold underline cursor-pointer">
                      {collapsed ? "Show" : "Hide"}
                    </button>
                  )}
                </div>
                {!collapsed && (
                  <ul className="divide-y divide-[#E5DDD0]/70">
                    {tasks.map((task) => (
                      <TaskRow
                        key={task.id}
                        task={task}
                        today={data.date}
                        busy={busyTaskId === task.id}
                        onChange={changeTask}
                        onOpenGuest={onInspectGuest}
                      />
                    ))}
                  </ul>
                )}
              </div>
            );
          })}
        </section>

        <div className="space-y-3">
          <Section
            icon={<CreditCard className="w-4 h-4 text-emerald-700" />}
            title="Payments due"
            count={data.payments.length}
            empty="No payment is due in the next 14 days."
          >
            {data.payments.map((p) => (
              <Row
                key={p.trip_id}
                name={`${p.client_name}, ${usd(p.amount)}`}
                detail={`${p.kind} for ${p.retreat}, due ${formatDay(p.due_date)}`}
                note={p.days_until < 0 ? `${-p.days_until} ${p.days_until === -1 ? "day" : "days"} late` : relativeDays(p.days_until)}
                urgent={p.days_until <= 0}
                onOpen={() => onInspectTrip(p.trip_id)}
              />
            ))}
          </Section>

          {data.on_retreat.length > 0 && (
            <Section
              icon={<CheckCircle2 className="w-4 h-4 text-emerald-700" />}
              title="On retreat now"
              count={data.on_retreat.length}
              empty=""
            >
              {data.on_retreat.map((trip) => departureRow(trip, `until ${formatDay(trip.end_date)}`))}
            </Section>
          )}

          <Section
            icon={<PlaneLanding className="w-4 h-4 text-[#C07D63]" />}
            title="Arriving soon"
            count={data.arrivals.length}
            empty="Nobody arrives in the next 30 days."
          >
            {data.arrivals.map((trip) => departureRow(trip, relativeDays(trip.days_until)))}
          </Section>

          <Section
            icon={<Plane className="w-4 h-4 text-blue-700" />}
            title="No flight on file"
            count={data.missing_flights.length}
            empty="Every guest arriving in the next 60 days has a flight."
          >
            {data.missing_flights.map((trip) => (
              <Row
                key={trip.trip_id}
                name={trip.client_name}
                detail={`${trip.retreat}, ${trip.dates}`}
                note={relativeDays(trip.days_until)}
                urgent={trip.days_until <= 14}
                onOpen={() => onInspectTrip(trip.trip_id)}
              />
            ))}
          </Section>

          <Section
            icon={<AlertTriangle className="w-4 h-4 text-amber-700" />}
            title="Passports to check"
            count={data.passports.length}
            empty="Every upcoming guest has a valid passport on file."
          >
            {data.passports.map((p) => (
              <Row
                key={p.client_id}
                name={p.client_name}
                detail={`${passportLabel(p.status)}${p.passport_expiry ? `, expires ${formatDay(p.passport_expiry)}` : ""}. ${p.retreat}`}
                note={`travels ${relativeDays(p.days_until)}`}
                urgent={p.blocks_travel}
                onOpen={() => onInspectGuest(p.client_id)}
              />
            ))}
          </Section>

          {data.birthdays.length > 0 && (
            <Section icon={<Cake className="w-4 h-4 text-[#C07D63]" />} title="Birthdays" count={data.birthdays.length} empty="">
              {data.birthdays.map((b) => (
                <Row
                  key={b.client_id}
                  name={b.client_name}
                  detail={formatDay(b.date)}
                  note={relativeDays(b.days_until)}
                  onOpen={() => onInspectGuest(b.client_id)}
                />
              ))}
            </Section>
          )}
        </div>
      </div>
    </div>
  );
}
