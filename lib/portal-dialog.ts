/**
 * Kai's own messages and questions, in place of the browser's alert, confirm and prompt boxes.
 * PortalDialogs, mounted once in the portal layout, shows them.
 */
export type NoticeTone = "success" | "error";

/** One thing to press on a message, such as Undo. It resolves to what to say next, or nothing. */
export interface NoticeAction {
  label: string;
  run: () => Promise<string | void>;
}

export interface Notice {
  id: number;
  message: string;
  tone: NoticeTone;
  action?: NoticeAction;
}

export interface Question {
  title: string;
  /** What will happen. Line breaks are kept. */
  body?: string;
  confirmLabel: string;
  /** Deletes, cancels or cannot be undone: the safe answer is preselected. */
  danger?: boolean;
  /** Asks for a line of text as well. */
  input?: { label: string; value?: string; placeholder?: string; readOnly?: boolean };
}

export interface PendingQuestion extends Question {
  id: number;
  /** The typed text, "" when no text was asked for, or null when the question was dismissed. */
  answer: (value: string | null) => void;
}

interface DialogState {
  notices: Notice[];
  questions: PendingQuestion[];
}

const MAX_NOTICES = 3;

export const NO_DIALOGS: DialogState = { notices: [], questions: [] };
let state = NO_DIALOGS;
let lastId = 0;
const listeners = new Set<() => void>();

function update(next: Partial<DialogState>) {
  state = { ...state, ...next };
  listeners.forEach((listener) => listener());
}

export const readDialogs = () => state;

export function subscribeToDialogs(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    // Leaving the portal answers whatever was still open, so no save waits for ever.
    if (listeners.size === 0) state.questions.forEach((question) => question.answer(null));
  };
}

/** Shows a short message. An error stays until it is dismissed. */
export function notify(message: string, tone: NoticeTone = "success", action?: NoticeAction) {
  const others = state.notices.filter((notice) => notice.message !== message);
  update({ notices: [...others, { id: ++lastId, message, tone, action }].slice(-MAX_NOTICES) });
}

/** For the CRM tabs, which mark a problem by starting the message with "Notice:". */
export function notifyFromTab(message: string) {
  const problem = message.match(/^Notice:\s*([\s\S]*)$/);
  if (problem) notify(problem[1], "error");
  else notify(message);
}

export function dismissNotice(id: number) {
  update({ notices: state.notices.filter((notice) => notice.id !== id) });
}

function ask(question: Question): Promise<string | null> {
  return new Promise((resolve) => {
    const id = ++lastId;
    const answer = (value: string | null) => {
      update({ questions: state.questions.filter((pending) => pending.id !== id) });
      resolve(value);
    };
    update({ questions: [...state.questions, { ...question, id, answer }] });
  });
}

/** Resolves to true only when the person presses the confirm button. */
export const askToConfirm = async (question: Omit<Question, "input">): Promise<boolean> => (await ask(question)) !== null;

/** Resolves to the typed text without surrounding spaces, or null when it was dismissed or left empty. */
export const askForText = async (question: Question & { input: NonNullable<Question["input"]> }): Promise<string | null> =>
  (await ask(question))?.trim() || null;
